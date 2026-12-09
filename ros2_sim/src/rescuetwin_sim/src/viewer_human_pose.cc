#include <chrono>
#include <filesystem>
#include <fstream>
#include <iomanip>
#include <limits>
#include <string>

#include <gz/plugin/Register.hh>
#include <gz/sim/System.hh>
#include <gz/sim/Util.hh>
#include <gz/sim/components/Model.hh>
#include <gz/sim/components/Name.hh>
#include <gz/sim/components/ParentEntity.hh>
#include <sdf/Element.hh>

namespace rescuetwin
{
class ViewerHumanPose : public gz::sim::System,
                        public gz::sim::ISystemConfigure,
                        public gz::sim::ISystemPostUpdate
{
  public: void Configure(const gz::sim::Entity &entity,
                         const std::shared_ptr<const sdf::Element> &config,
                         gz::sim::EntityComponentManager &,
                         gz::sim::EventManager &) override
  {
    this->world = entity;
    this->output = config->Get<std::string>("output");
    this->pending = this->output.string() + ".next";
  }

  public: void PostUpdate(const gz::sim::UpdateInfo &,
                          const gz::sim::EntityComponentManager &ecm) override
  {
    const auto now = std::chrono::steady_clock::now();
    if (now < this->nextSample)
      return;
    this->nextSample = now + std::chrono::milliseconds(200);

    const auto human = ecm.EntityByComponents(gz::sim::components::Model(),
        gz::sim::components::Name("search_human"), gz::sim::components::ParentEntity(this->world));
    // The launcher reads this file directly. It is independent of ROS and policy observations.
    std::ofstream file(this->pending);
    if (human == gz::sim::kNullEntity)
    {
      file << "null\n";
    }
    else
    {
      const auto pose = gz::sim::worldPose(human, ecm);
      const auto &position = pose.Pos();
      const auto &rotation = pose.Rot();
      file << std::setprecision(std::numeric_limits<double>::max_digits10)
           << "{\"x\":" << position.X() << ",\"y\":" << position.Y() << ",\"z\":" << position.Z()
           << ",\"rotation\":[" << rotation.X() << "," << rotation.Y() << ","
           << rotation.Z() << "," << rotation.W() << "]}\n";
    }
    file.close();
    if (file)
    {
      std::error_code error;
      std::filesystem::rename(this->pending, this->output, error);
    }
  }

  private: gz::sim::Entity world{gz::sim::kNullEntity};
  private: std::filesystem::path output;
  private: std::filesystem::path pending;
  private: std::chrono::steady_clock::time_point nextSample{};
};
}

GZ_ADD_PLUGIN(rescuetwin::ViewerHumanPose, gz::sim::System,
              gz::sim::ISystemConfigure, gz::sim::ISystemPostUpdate)
